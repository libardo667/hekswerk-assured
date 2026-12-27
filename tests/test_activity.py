"""Reviews follow work. Conversation keeps outstanding work listed without dispatching a reviewer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import io
import itertools
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from assurance import antigravity, attribution, claude, cli, codex, continuity, lifecycle, scope
from assurance.events import Event, Notice

ADAPTERS = {"codex": codex, "claude": claude, "antigravity": antigravity}


class Activity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.data = self.home / ".private"
        self.git = shutil.which("git")
        self.mine, self.peer = self.home / "mine", self.home / "peer"
        for root in (self.mine, self.peer):
            subprocess.run([self.git, "init", "-q", str(root)], check=True)
        env = patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home))
        env.start()
        self.addCleanup(env.stop)

    def send(self, p, kind, cwd=None, turn="t", child=False, **extra):
        """One native payload per client, including the shape of a subagent's tool call."""
        cwd = str(cwd or self.home)
        if p == "antigravity":
            raw = dict(conversationId="child" if child else "s", rootConversationId="s", cwd=cwd,
                       lastUserInput=turn, invocationNum=0, executionNum=0, fullyIdle=True,
                       terminationReason="NO_TOOL_CALL",
                       hookEventName="PreInvocation" if kind == "UserPromptSubmit" else kind)
            if "prompt" in extra:
                raw["lastUserInput"] = extra.pop("prompt")
            if "tool_name" in extra:
                args = extra.pop("tool_input")
                name = extra.pop("tool_name")
                raw["toolCall"] = (dict(name="run_command", args={"CommandLine": args["command"]}) if name == "Bash"
                                   else dict(name="write_to_file", args={"TargetFile": args["file_path"]}))
        else:
            raw = dict(hook_event_name=kind, session_id="s", cwd=cwd, prompt=turn, stop_hook_active=False)
            # Codex reports the child's own turn. Claude repeats the parent's prompt.
            raw["turn_id" if p == "codex" else "prompt_id"] = "child-turn" if child and p == "codex" else turn
            if child:
                raw.update(agent_id="child", agent_type="general-purpose")
        return lifecycle.handle(self.data, p, ADAPTERS[p], raw | extra, self.git)

    def start(self, p, **kw):
        return self.send(p, "UserPromptSubmit", **kw)

    def stop(self, p, **kw):
        return self.send(p, "Stop", **kw)

    def bash(self, p, command, **kw):
        return self.send(p, "PreToolUse", tool_name="Bash", tool_input={"command": command}, **kw)

    def write(self, p, path, **kw):
        self.send(p, "PreToolUse", tool_name="Write", tool_input={"file_path": str(path)}, **kw)
        path.write_text(path.name + str(kw))

    def pending(self):
        return {row["name"] for _, row in continuity.entries(self.data)}

    def quiet(self, answer):
        self.assertNotIsInstance(answer, str, answer)

    def clients(self):
        for p in ADAPTERS:
            for root in (self.mine, self.peer):
                for item in root.iterdir():
                    if item.name != ".git":
                        item.unlink()
            shutil.rmtree(self.data, ignore_errors=True)
            yield p

    def test_chat_keeps_pending_work_without_a_reviewer(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.assertIn("mine/edit", self.stop(p))
            for i in range(3):
                self.start(p, turn=str(i))
                (self.peer / str(i)).touch()
                self.quiet(self.stop(p, turn=str(i)))
                self.assertEqual(self.pending(), {"mine"})
            self.start(p, turn="work")
            self.bash(p, "make -C mine", turn="work")
            reason = self.stop(p, turn="work")
            self.assertIn("mine/edit", reason)
            self.assertNotIn("peer/", reason)

    def test_looking_at_a_checkout_creates_no_debt(self):
        for p in self.clients():
            self.start(p)
            self.bash(p, "cd peer && git status --short 2>/dev/null | head -5; git log -1")
            (self.peer / "concurrent").touch()
            self.assertIsNone(self.stop(p))
            self.assertEqual(self.pending(), set())
            # Working elsewhere next does not inherit it either.
            self.start(p, turn="next")
            self.bash(p, "git -C peer log -1", turn="next")
            self.write(p, self.mine / "edit", turn="next")
            (self.peer / "again").touch()
            reason = self.stop(p, turn="next")
            self.assertIn("mine/edit", reason)
            self.assertNotIn("peer/again", reason)
            self.assertEqual(self.pending(), {"mine"})

    def test_project_chat_ignores_a_concurrent_writer_until_retry(self):
        for p in self.clients():
            self.start(p, cwd=self.mine)
            (self.mine / "unseen").touch()
            self.assertIsNone(self.stop(p, cwd=self.mine))
            self.assertEqual(self.pending(), set())
            self.start(p, cwd=self.mine, turn="retry", prompt="[assurance retry] look again")
            (self.mine / "second").touch()
            reason = self.stop(p, cwd=self.mine, turn="retry")
            self.assertIn('"second"', reason)
            self.assertIn("Read-only", reason)  # Nobody here is known to have written it.

    def test_subagent_work_counts(self):
        for p in self.clients():
            for cwd in (self.home, self.mine):
                turn = cwd.name
                self.start(p, cwd=cwd, turn=turn)
                self.write(p, self.mine / turn, cwd=cwd, turn=turn, child=True)
                self.assertIn(turn, self.stop(p, cwd=cwd, turn=turn) or "")

    def test_a_reviewers_commands_never_compete_with_review_evidence(self):
        """Evidence cannot wait for a lock. Another reviewer's tool call must not hold it."""
        from assurance.storage import locked
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.assertTrue(self.stop(p))
            path = next((self.data / "sessions").glob("*.json"))
            with locked(path.with_suffix(".lock")), patch("assurance.storage.time.sleep", side_effect=AssertionError):
                for command in ("git -C mine diff", "make -C mine check"):
                    self.bash(p, command, child=True)
            self.assertFalse(path.with_suffix(".lost").exists())

    def test_an_edit_elsewhere_does_not_involve_the_shells_directory(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit", cwd=self.peer) if p == "claude" else (
                self.bash(p, "git -C peer status"), self.write(p, self.mine / "edit"))
            (self.peer / "concurrent").touch()
            reason = self.stop(p)
            self.assertIn("mine/edit", reason)
            self.assertNotIn("peer/concurrent", reason)

    def test_each_project_stays_pending_on_its_own(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.assertTrue(self.stop(p))
            self.start(p, turn="next")
            self.write(p, self.peer / "edit", turn="next")
            self.assertIn("peer/edit", self.stop(p, turn="next"))
            self.assertEqual(self.pending(), {"mine", "peer"})

    def during_snapshot(self, repo, action):
        """Run something while another tool's hook is reading a checkout under the lock."""
        from assurance import workspace
        real, fired = workspace.snapshot, []

        def scan(root, *args, **kw):
            if root == repo and not fired:
                fired.append(True)
                action()
            return real(root, *args, **kw)
        return patch.object(workspace, "snapshot", scan)

    def test_work_survives_an_interruption_during_another_tools_hook(self):
        """The running hook closes the turn itself, so it must also save what the turn owes."""
        import threading
        from assurance.storage import atomic, encode, read
        for p in self.clients():
            for end in ("cancel", "prompt", "lost"):
                name = "early " + end
                self.start(p, turn=end)
                self.write(p, self.mine / name, turn=end)
                path = next((self.data / "sessions").glob("*.json"))
                threads = []

                def interrupt():
                    if end == "lost":
                        atomic(path.with_suffix(".lost"), encode(read(path.with_suffix(".current"))))
                    elif end == "cancel":
                        with self.assertRaises(BlockingIOError):
                            if p == "antigravity":
                                self.stop(p, turn=end, terminationReason="USER_CANCELED")
                            elif p == "claude":
                                self.send(p, "PostToolUseFailure", turn=end, is_interrupt=True)
                            else:
                                self.send(p, "Interrupt", turn=end)
                    else:
                        before = read(path.with_suffix(".current"))
                        threads.append(threading.Thread(target=self.start, args=(p,), kwargs=dict(turn="new")))
                        threads[0].start()
                        while threads[0].is_alive() and read(path.with_suffix(".current")) == before:
                            pass
                        self.assertNotEqual(read(path.with_suffix(".current")), before)

                with self.during_snapshot(self.peer, interrupt):
                    self.bash(p, "make -C peer", turn=end, child=True)
                for thread in threads:
                    thread.join()
                # The interrupted command may still run, so its own checkout can be owed too.
                self.assertIn("mine", self.pending(), (p, end))
                # A prompt that met a busy hook still gets its own baseline.
                if end != "prompt":
                    self.start(p, turn="new")
                self.write(p, self.mine / ("late " + end), turn="new")
                reason = self.stop(p, turn="new") or ""
                self.assertIn("mine/" + name, reason)
                self.assertIn("mine/late " + end, reason)
                (self.mine / name).unlink()
                (self.mine / ("late " + end)).unlink()
                self.stop(p, turn="new", stop_hook_active=True)
                self.start(p, turn="clean")
                self.stop(p, turn="clean")
                self.assertEqual(self.pending(), set())

    def test_a_later_turn_cannot_erase_the_record_of_earlier_work(self):
        """Project tool calls take no lock, so only their marker says the first turn worked."""
        from assurance import lifecycle as life
        for p in self.clients():
            self.start(p, cwd=self.mine)
            self.write(p, self.mine / "first", cwd=self.mine)
            with patch.object(life, "session_lock", side_effect=BlockingIOError), self.assertRaises(BlockingIOError):
                self.start(p, cwd=self.mine, turn="failed")
            self.bash(p, "make", cwd=self.mine, turn="failed")
            self.start(p, cwd=self.mine, turn="next")
            self.assertEqual(self.pending(), {"mine"})

    def test_an_unreadable_lookup_does_not_end_the_turn(self):
        from assurance import workspace
        real = workspace.snapshot

        def limited(root, *args, **kw):
            if root == self.peer:
                raise ValueError("snapshot byte limit")
            return real(root, *args, **kw)
        for p in self.clients():
            with patch.object(workspace, "snapshot", limited):
                self.start(p)
                self.bash(p, "git -C peer status")
                self.write(p, self.mine / "edit")
                self.assertIn("mine/edit", self.stop(p) or "")

    def test_lookups_never_take_the_place_of_work(self):
        for p in self.clients():
            self.start(p)
            for i in range(13):
                look = self.home / f"look{i}"
                subprocess.run([self.git, "init", "-q", str(look)], check=True)
                self.bash(p, f"git -C look{i} status")
            self.write(p, self.mine / "edit")
            self.assertIn("mine/edit", self.stop(p) or "")

    def test_work_after_the_turn_closed_is_kept(self):
        """Another Stop hook, or a slow subagent, can keep working after our last Stop."""
        for p in self.clients():
            for cwd in (self.home, self.mine):
                for child in (False, True):
                    names = [f"{cwd.name} {child} {i}" for i in range(2)]
                    self.start(p, cwd=cwd)
                    self.quiet(self.stop(p, cwd=cwd))
                    self.write(p, self.mine / names[0], cwd=cwd, child=child)
                    told = self.stop(p, cwd=cwd, stop_hook_active=True, executionNum=1)
                    self.quiet(told)
                    self.write(p, self.mine / names[1], cwd=cwd, child=child)
                    self.start(p, cwd=cwd, turn="chat")
                    again = self.stop(p, cwd=cwd, turn="chat")
                    # Said once, whichever reply comes first.
                    self.assertEqual([("Review pending" in x.text) for x in (told, again) if x], [True], (p, names))
                    self.start(p, cwd=cwd, turn="work")
                    self.write(p, self.mine / "late", cwd=cwd, turn="work")
                    reason = self.stop(p, cwd=cwd, turn="work")
                    for name in (*names, "late"):
                        self.assertIn(name, reason, (p, cwd))
                        (self.mine / name).unlink()
                    self.stop(p, cwd=cwd, turn="work", stop_hook_active=True, executionNum=1)
                    self.start(p, cwd=cwd, turn="clean")
                    self.stop(p, cwd=cwd, turn="clean")
                    self.assertEqual(self.pending(), set())

    def pause(self, p, **kw):
        """The agent stops because the user has to decide something."""
        out = "assured-pause-" + json.loads(next((self.data / "sessions").glob("*.current")).read_text())["id"][:16]
        extra = (dict(toolCall=dict(name="run_command", args={"CommandLine": "echo " + out}), result=out)
                 if p == "antigravity" else dict(tool_name="Bash", tool_input={"command": "echo " + out},
                                                 tool_response=out if p == "codex" else dict(stdout=out)))
        self.send(p, "PostToolUse", **kw, **extra)

    def test_a_late_subagent_still_belongs_to_the_open_turn(self):
        for p in self.clients():
            self.start(p, cwd=self.mine, prompt="migrate the customer database")
            self.quiet(self.stop(p, cwd=self.mine))
            path = next((self.data / "sessions").glob("*.json"))
            risks = lifecycle.load(path)["risks"]
            self.assertTrue(risks)
            self.write(p, self.mine / "delegated", cwd=self.mine, child=True)
            self.assertEqual(lifecycle.load(path)["risks"], risks)
            self.assertIn("delegated", self.stop(p, cwd=self.mine) or "", p)

    def test_an_edit_that_never_got_the_lock_is_kept(self):
        for p in self.clients():
            self.start(p, cwd=self.mine)
            with patch.object(lifecycle, "session_lock", side_effect=BlockingIOError), self.assertRaises(BlockingIOError):
                self.write(p, self.mine / "edit", cwd=self.mine)
            (self.mine / "edit").touch()
            self.start(p, cwd=self.mine, turn="next")
            self.assertEqual(self.pending(), {"mine"})

    def test_notes_do_not_involve_an_observed_checkout(self):
        for p in self.clients():
            self.data.mkdir(exist_ok=True)
            (self.data / "preferences.json").write_text(json.dumps(dict(observe={str(self.mine): attribution.identity(self.mine)})))
            self.start(p)
            self.write(p, self.home / "memory.md")
            (self.mine / "concurrent").touch()
            self.quiet(self.stop(p))
            self.assertEqual(self.pending(), set())

    def test_late_work_never_reopens_a_pause_or_a_cancellation(self):
        for p in self.clients():
            for end in ("pause", "cancel"):
                self.start(p, cwd=self.mine, turn=end)
                if end == "pause":
                    self.pause(p, cwd=self.mine, turn=end)
                elif p == "antigravity":
                    self.stop(p, cwd=self.mine, turn=end, terminationReason="USER_CANCELED")
                else:
                    kind = "Interrupt" if p == "codex" else "PostToolUseFailure"
                    self.send(p, kind, cwd=self.mine, turn=end, is_interrupt=True)
                self.write(p, self.mine / end, cwd=self.mine, turn=end, child=True)
                self.quiet(self.stop(p, cwd=self.mine, turn=end))
                self.start(p, cwd=self.mine, turn="next")
                self.assertEqual(self.pending(), {"mine"}, (p, end))
                (self.mine / end).unlink()
                self.stop(p, cwd=self.mine, turn="next")
                self.assertEqual(self.pending(), set())

    def test_a_finished_background_command_starts_no_review(self):
        """Its completion proves neither who wrote a change nor that the user wants to proceed."""
        done = "<task-notification>finished</task-notification>"
        tasks = [dict(type="shell", status="running")]
        for cwd in (self.home, self.mine):
            for end in ("quiet", "output", "pause", "cancel", "hold off"):
                next(self.clients())
                self.start("claude", cwd=cwd, turn="run")
                self.bash("claude", "make -C " + shlex.quote(str(self.mine)), cwd=cwd, turn="run")
                self.quiet(self.stop("claude", cwd=cwd, turn="run", background_tasks=tasks))
                if end == "output":
                    (self.mine / "generated").touch()
                elif end != "quiet":
                    self.start("claude", cwd=cwd, turn="work")
                    self.write("claude", self.mine / "edit", cwd=cwd, turn="work")
                    if end == "pause":
                        self.pause("claude", cwd=cwd, turn="work")
                    elif end == "cancel":
                        self.send("claude", "PostToolUseFailure", cwd=cwd, turn="work", is_interrupt=True)
                    else:
                        self.start("claude", cwd=cwd, turn="hold", prompt=end)
                    self.quiet(self.stop("claude", cwd=cwd, turn="hold" if end == "hold off" else "work",
                                         background_tasks=tasks))
                self.start("claude", cwd=cwd, turn="done", prompt=done)
                answer = self.stop("claude", cwd=cwd, turn="done")
                self.quiet(answer)
                self.assertEqual(self.pending(), set() if end in ("quiet", "output") else {"mine"}, end)

    def flat(self, parts):
        """How earlier versions saved a baseline. A home turn joined all checkouts into one list of files."""
        from assurance.storage import digest, encode
        if "" in parts:
            return {k: parts[""][k] for k in ("files", "head", "id")}
        files = {f"{rel}/{k}": v for rel, part in parts.items() for k, v in part["files"].items()}
        heads = {rel: part["head"] for rel, part in parts.items()}
        return dict(files=files, heads=heads, head="", id=digest(encode([heads, files])))

    def test_records_from_0_2_never_break_the_next_events(self):
        """An upgrade meets whatever 0.2.2 left behind. These are all the fields it saved."""
        from assurance.storage import atomic, digest, encode
        fields = set("""base_head baseline build generation history initial invocation last policy preferences previous
                     prompt provider risks round specialists started status token turn updated workspace""".split())
        for cwd in (self.mine, self.home):
            for stage in ("open", "reviewing", "closed"):
                for then in ("prompt", "tool", "stop"):
                    for p in self.clients():
                        with self.subTest(client=p, stage=stage, then=then, cwd=cwd.name):
                            self.start(p, cwd=cwd, turn="old")
                            if stage == "open" and then == "stop":
                                self.bash(p, "make -C " + shlex.quote(str(self.mine)), cwd=cwd, turn="old")
                            if stage != "open":
                                self.write(p, self.mine / "before", cwd=cwd, turn="old")
                                self.assertIn("before", self.stop(p, cwd=cwd, turn="old"))
                            path = next((self.data / "sessions").glob("*.json"))
                            state = {k: v for k, v in lifecycle.load(path).items() if k in fields} | dict(build="0.2.2")
                            if "baseline" in state:
                                state["baseline"] = self.flat(state["baseline"]["parts"])
                                state["initial"] = state["baseline"]["id"]
                            if stage == "closed":
                                state["status"] = "review_unresolved"
                                state.pop("baseline")
                            atomic(path, encode(dict(schema=1, state=state, checksum=digest(encode(state)))))
                            path.with_suffix(".work").unlink(missing_ok=True)
                            shutil.rmtree(self.data / "pending", ignore_errors=True)
                            if then == "tool":  # Upgraded in the middle of a turn.
                                self.write(p, self.mine / "during", cwd=cwd, turn="old")
                                reason = self.stop(p, cwd=cwd, turn="old")
                                if stage == "open":
                                    self.assertIn("during", reason or "")
                            elif then == "stop":
                                if stage == "open" and (cwd == self.mine or "mine" in state["baseline"]["heads"]):
                                    (self.mine / "during").touch()  # Edited before the upgrade.
                                    self.assertIn("during", self.stop(p, cwd=cwd, turn="old") or "")
                                else:
                                    self.quiet(self.stop(p, cwd=cwd, turn="old"))
                            self.start(p, cwd=cwd, turn="new")
                            self.write(p, self.mine / "after", cwd=cwd, turn="new")
                            reason = self.stop(p, cwd=cwd, turn="new") or ""
                            self.assertIn("after", reason)
                            if then == "tool" and stage == "open":
                                self.assertIn("during", reason)

    HANDBACK = ('<agent-message from="a1b2">\n[Subagent hand-back] The text below is the final report of a subagent '
                'this session delegated to. The report follows:\n  assured-review-{0} final\n</agent-message>')

    def report(self, p, reason, delivered=True, **kw):
        """The reviewer hands in its answer, or only appears to."""
        token = reason.split("]")[0].split()[-1]
        final = f'assured-review-{token} final\nassured-pair-{token} [["a",1,1],["b",0,1]]'
        if p != "antigravity":
            self.send(p, "SubagentStop", agent_id="r", agent_type="hekswerk_reviewer", last_assistant_message=final, **kw)
        elif delivered:
            self.send(p, "PostToolUse", result="started", **kw, toolCall=dict(
                name="invoke_subagent", args={"Subagents": [{"TypeName": antigravity.ROLE}]}))
            self.send(p, "PostToolUse", child=True, result="sent", **kw, toolCall=dict(
                name="send_message", args={"Recipient": "s", "Message": final}))

    def attest(self, p, reason, outcome, compared=True, **kw):
        """The parent compares and records the outcome."""
        token = reason.split("]")[0].split()[-1]

        def ran(command, line):
            extra = (dict(result=line) if p == "antigravity" else
                     dict(tool_response={"stdout": line} if p == "claude" else line))
            self.send(p, "PostToolUse", tool_name="Bash", tool_input={"command": command}, **extra, **kw)

        if compared:
            ran("./compare assured-check-" + token, f'assured-check-{token} [["a",1,1,1],["b",0,0,1]]')
        ran(f"echo assured-{token} {outcome}", f"assured-{token} {outcome}")

    def answer(self, p, reason, outcome, **kw):
        """Finish a round. Silence and a pass without evidence are answers too."""
        if outcome != "silence":
            passed = outcome == "passed"
            self.report(p, reason, delivered=passed, **kw)
            self.attest(p, reason, "checked passed" if outcome in ("passed", "unsupported") else "unresolved " + outcome,
                        compared=passed, **kw)
        again = self.stop(p, stop_hook_active=True, **kw)
        if outcome == "unsupported" and p != "antigravity":
            self.assertIn("Pass rejected", again)  # The one chance to add evidence.
            again = self.stop(p, stop_hook_active=True, **kw)
        self.quiet(again)

    def test_the_same_files_are_asked_about_once(self):
        """A failed or postponed review used to be requested again after every later command."""
        for outcome in ("failed", "incomplete", "silence", "unsupported"):
            for cwd in (self.home, self.mine):
                for p in self.clients():
                    with self.subTest(client=p, outcome=outcome, cwd=cwd.name):
                        self.start(p, cwd=cwd)
                        self.write(p, self.mine / "edit", cwd=cwd)
                        self.answer(p, self.stop(p, cwd=cwd), outcome, cwd=cwd)
                        for turn in ("one", "two"):
                            self.start(p, cwd=cwd, turn=turn)
                            self.bash(p, "make -C " + shlex.quote(str(self.mine)), cwd=cwd, turn=turn)
                            self.quiet(self.stop(p, cwd=cwd, turn=turn))
                            self.assertEqual(self.pending(), {"mine"})
                        # Losing a later turn does not make old files new.
                        self.start(p, cwd=cwd, turn="lost")
                        self.bash(p, "make -C " + shlex.quote(str(self.mine)), cwd=cwd, turn="lost")
                        self.start(p, cwd=cwd, turn="three")
                        self.bash(p, "make -C " + shlex.quote(str(self.mine)), cwd=cwd, turn="three")
                        self.quiet(self.stop(p, cwd=cwd, turn="three"))
                        # Asking for it, or changing something, does.
                        self.start(p, cwd=cwd, turn="ask", prompt="[assurance retry] again")
                        self.assertIn("edit", self.stop(p, cwd=cwd, turn="ask", prompt="[assurance retry] again"))
                        self.start(p, cwd=cwd, turn="more")
                        self.write(p, self.mine / "more", cwd=cwd, turn="more")
                        reason = self.stop(p, cwd=cwd, turn="more")
                        self.assertIn("more", reason)
                        self.assertIn("edit", reason)

    def test_an_interrupted_or_paused_review_is_asked_for_again(self):
        """Nobody answered that request yet."""
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.assertTrue(self.stop(p))
            self.start(p, turn="next")
            self.bash(p, "make -C mine", turn="next")
            self.assertIn("mine/edit", self.stop(p, turn="next"))

    def wipe(self, path):
        """Git marks its objects read-only, and Windows deletes no read-only file."""
        for item in path.rglob("*"):
            if not item.is_symlink():
                item.chmod(0o700)
        shutil.rmtree(path, ignore_errors=not path.exists())

    def run_git(self, repo, *args):
        subprocess.run([self.git, "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.org", *args],
                       check=True, capture_output=True)

    def test_an_interrupted_retry_is_asked_for_again(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.answer(p, self.stop(p), "failed")
            self.start(p, turn="retry", prompt="[assurance retry] again")
            self.assertTrue(self.stop(p, turn="retry", prompt="[assurance retry] again"))
            self.start(p, turn="next")  # The retry was interrupted before anyone answered.
            self.bash(p, "make -C mine", turn="next")
            self.assertIn("mine/edit", self.stop(p, turn="next") or "")

    def test_staging_or_committing_reviewed_files_asks_nothing(self):
        for cwd in (self.home, self.mine):
            for outcome in ("passed", "incomplete"):
                for p in self.clients():
                    with self.subTest(client=p, outcome=outcome, cwd=cwd.name):
                        self.wipe(self.mine / ".git")
                        self.run_git(self.home, "init", "-q", str(self.mine))
                        self.start(p, cwd=cwd)
                        self.write(p, self.mine / "edit", cwd=cwd)
                        self.answer(p, self.stop(p, cwd=cwd), outcome, cwd=cwd)
                        left = set() if outcome == "passed" else {"mine"}
                        self.assertEqual(self.pending(), left)
                        for turn, args in (("add", ["add", "-A"]), ("commit", ["commit", "-qm", "done"])):
                            self.start(p, cwd=cwd, turn=turn)
                            self.bash(p, "git -C " + shlex.quote(str(self.mine)) + " " + shlex.join(args), cwd=cwd, turn=turn)
                            self.run_git(self.mine, *args)
                            self.quiet(self.stop(p, cwd=cwd, turn=turn))
                            self.assertEqual(self.pending(), left)
                        self.start(p, cwd=cwd, turn="more")
                        self.write(p, self.mine / "more", cwd=cwd, turn="more")
                        self.assertIn("more", self.stop(p, cwd=cwd, turn="more") or "")

    def test_a_removed_checkout_never_silences_another(self):
        """A deleted worktree once ended every later review in the same conversation."""
        for p in self.clients():
            for place in ("mine/wt/b", "sibling"):
                for when in ("later turn", "same turn", "same turn, unfinished"):
                    with self.subTest(client=p, place=place, when=when):
                        shutil.rmtree(self.data, ignore_errors=True)
                        for root in (self.mine, self.home / "sibling"):
                            self.wipe(root)
                        self.run_git(self.home, "init", "-q", str(self.mine))
                        self.run_git(self.mine, "commit", "--allow-empty", "-qm", "root")
                        other = self.home / place
                        self.start(p)
                        self.bash(p, "git -C mine worktree add " + str(other))
                        self.run_git(self.mine, "worktree", "add", "-q", str(other), "-b", "b")
                        self.write(p, other / "edit")
                        turn = "t"
                        if when == "later turn":
                            self.answer(p, self.stop(p), "incomplete")
                            self.assertIn(place, self.pending())
                            turn = "later"
                            self.start(p, turn=turn)
                        if when != "same turn, unfinished":
                            self.write(p, self.mine / "merged", turn=turn)
                        self.bash(p, "git -C mine worktree remove --force " + str(other), turn=turn)
                        self.run_git(self.mine, "worktree", "remove", "--force", str(other))
                        self.assertEqual("mine/merged" in (self.stop(p, turn=turn) or ""), when != "same turn, unfinished")
                        self.start(p, turn="after")
                        self.write(p, self.mine / "after", turn="after")
                        reason = self.stop(p, turn="after") or ""
                        self.assertIn("mine/after", reason)
                        self.answer(p, reason, "passed", turn="after")
                        self.start(p, turn="chat")
                        self.assertIsNone(self.stop(p, turn="chat"))  # Nobody can continue it. Do not nag.
                        # If it comes back, so does its unreviewed work.
                        self.run_git(self.mine, "worktree", "add", "-q", str(other), "b")
                        (other / "edit").touch()
                        self.start(p, turn="ask", prompt="[assurance retry]")
                        self.assertIn(place + "/edit", self.stop(p, turn="ask", prompt="[assurance retry]") or "")

    def test_one_unreadable_project_never_silences_another(self):
        for p in self.clients():
            for ask in (False, True):
                with self.subTest(client=p, ask=ask):
                    shutil.rmtree(self.data, ignore_errors=True)
                    self.start(p)
                    for root in (self.mine, self.peer):
                        self.write(p, root / "edit")
                    self.start(p, turn="next", prompt="[assurance retry]" if ask else "next")
                    if not ask:
                        for root in (self.mine, self.peer):
                            self.write(p, root / "edit", turn="next")
                    config = self.peer / ".git" / "config"
                    good = config.read_text()
                    config.write_text("[broken")
                    try:
                        reason = self.stop(p, turn="next", prompt="[assurance retry]" if ask else "next") or ""
                    finally:
                        config.write_text(good)
                    self.assertIn("mine/edit", reason)
                    self.assertNotIn("peer/edit", reason)
                    self.assertIn('Outside this review (untrusted checkout names): ["peer"]', reason)
                    self.answer(p, reason, "passed", turn="next")
                    self.assertEqual(self.pending(), {"peer"})
                    self.start(p, turn="later")
                    self.write(p, self.peer / "later", turn="later")
                    self.assertIn("peer/edit", self.stop(p, turn="later") or "")

    def test_one_unreadable_project_never_hides_work_named_beside_it(self):
        """The order in which a command names its projects must not matter."""
        third = self.home / "third"
        self.run_git(self.home, "init", "-q", str(third))
        for order in itertools.permutations((self.mine, self.peer, third)):
            for p in self.clients():
                with self.subTest(client=p, order=[r.name for r in order]):
                    for item in third.glob("*.txt"):
                        item.unlink()
                    config = self.peer / ".git" / "config"
                    good = config.read_text()
                    self.start(p)
                    config.write_text("[broken")
                    try:
                        with self.assertRaisesRegex(ValueError, "Git inventory failed"):
                            self.bash(p, "tool " + shlex.join(map(str, order)))
                        for root in order:
                            (root / "made.txt").touch()
                        reason = self.stop(p) or ""
                    finally:
                        config.write_text(good)
                    self.assertIn("mine/made.txt", reason)
                    self.assertIn("third/made.txt", reason)
                    self.assertIn("could not be read before work there", reason)

    def test_work_elsewhere_during_a_review_stays_pending(self):
        """The open review keeps its scope. The other project gets its own record."""
        for p in self.clients():
            for how in ("edit", "command", "subagent"):
                for outcome in ("passed", "failed"):
                    with self.subTest(client=p, how=how, outcome=outcome):
                        shutil.rmtree(self.data, ignore_errors=True)
                        for item in (*self.mine.glob("*.py"), *self.peer.glob("*.py")):
                            item.unlink()
                        self.start(p)
                        self.write(p, self.mine / "api.py")
                        reason = self.stop(p)
                        if how == "command":
                            self.bash(p, "make -C peer")
                            (self.peer / "caller.py").touch()
                        else:
                            self.write(p, self.peer / "caller.py", child=how == "subagent")
                        self.write(p, self.peer / "second.py")  # The first start stays.
                        self.answer(p, reason, outcome)
                        self.assertEqual(self.pending(), {"peer"} if outcome == "passed" else {"mine", "peer"})
                        self.start(p, turn="next")
                        self.write(p, self.peer / "next.py", turn="next")
                        again = self.stop(p, turn="next") or ""
                        for name in ("caller", "second", "next"):
                            self.assertIn(f"peer/{name}.py", again)
                        self.assertNotIn("mine/api.py", again)

    def test_the_reviewers_own_checks_are_not_this_conversations_work(self):
        """A test run by the reviewer once made this conversation answer for another agent's edits."""
        for p in self.clients():
            if p == "antigravity":
                continue  # Its reviewer has no shell.
            who = dict(agent_id="r", agent_type="hekswerk_reviewer")
            self.start(p)
            self.write(p, self.mine / "edit")
            reason = self.stop(p)
            self.bash(p, "make -C peer check", child=True, **who)
            (self.peer / "another agent").touch()
            self.assertEqual(self.pending(), {"mine"})
            self.answer(p, reason, "passed")
            self.assertEqual(self.pending(), set())
            # The user can chat while a reviewer is still testing.
            self.start(p, turn="chat")
            self.bash(p, "make -C peer check", child=True, **who, **({"prompt_id": "chat"} if p == "claude" else {}))
            (self.peer / "another agent").write_text("more")
            self.quiet(self.stop(p, turn="chat"))
            self.assertEqual(self.pending(), set())
            # An edit always counts, whoever makes it.
            self.start(p, turn="edit")
            self.write(p, self.peer / "edit", child=True, **who, **({"prompt_id": "edit"} if p == "claude" else {}))
            self.assertIn("peer/edit", self.stop(p, turn="edit") or "")

    def test_a_nested_project_belongs_to_the_review_that_reads_it(self):
        for p in self.clients():
            for kind in ("submodule", "embedded", "new", "ignored"):
                with self.subTest(client=p, kind=kind):
                    shutil.rmtree(self.data, ignore_errors=True)
                    source = self.home / "source"
                    for root in (self.mine, source):
                        self.wipe(root)
                        self.run_git(self.home, "init", "-q", str(root))
                        (root / "file").write_text("first")
                        self.run_git(root, "add", "-A")
                        self.run_git(root, "commit", "-qm", "first")
                    sub = self.mine / "sub"
                    if kind == "submodule":
                        self.run_git(self.mine, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "sub")
                    elif kind != "new":
                        self.run_git(self.home, "clone", "-q", str(source), str(sub))
                    if kind == "ignored":
                        (self.mine / ".git" / "info" / "exclude").write_text("sub\n")
                    self.start(p)
                    self.write(p, self.mine / "edit")
                    reason = self.stop(p)
                    self.report(p, reason)
                    if kind == "new":
                        self.run_git(self.home, "clone", "-q", str(source), str(sub))
                    self.write(p, self.mine / "edit")
                    (self.mine / "edit").write_text("repaired")
                    self.write(p, sub / "file")
                    self.attest(p, reason, "repaired passed")
                    again = self.stop(p, stop_hook_active=True, executionNum=1) or ""
                    apart = kind == "ignored"  # Nobody reviews that one here.
                    self.assertEqual("mine/sub/file" in again, not apart)
                    self.assertEqual("Outside this review" in again, apart)
                    self.answer(p, again, "passed")
                    self.assertEqual(self.pending(), {"mine/sub"} if apart else set())
                    self.start(p, turn="next")
                    self.bash(p, "make -C mine/sub", turn="next")
                    self.assertEqual("mine/sub/file" in (self.stop(p, turn="next") or ""), apart)
                self.wipe(self.mine / "sub")

    def test_a_nested_project_keeps_its_start_when_the_review_fails(self):
        for p in self.clients():
            sub = self.mine / "sub"
            for other in (False, True):
                with self.subTest(client=p, other=other):
                    shutil.rmtree(self.data, ignore_errors=True)
                    (self.mine / "edit").unlink(missing_ok=True)
                    self.run_git(self.home, "init", "-q", str(sub))
                    (sub / "tracked").touch()
                    self.start(p)
                    # The project around it is under review, or only pending from an earlier turn.
                    self.write(p, self.mine / "edit")
                    if other:
                        self.answer(p, self.stop(p), "failed")
                        self.start(p, turn="t2")
                        self.write(p, self.peer / "edit", turn="t2")
                    turn = {"turn": "t2"} if other else {}
                    reason = self.stop(p, **turn)
                    self.write(p, sub / "repair", **turn)
                    self.answer(p, reason, "failed", **turn)
                    self.start(p, turn="t3")
                    self.write(p, sub / "later", turn="t3")
                    again = self.stop(p, turn="t3") or ""
                    self.assertIn("mine/sub/repair", again)
                    self.assertIn("mine/sub/later", again)
                    self.answer(p, again, "passed", turn="t3")
                    self.assertNotIn("mine/sub", self.pending())
                self.wipe(sub)

    def test_a_failed_review_covers_the_nested_project_too(self):
        """Its files were part of that review, so they are not asked about again unchanged."""
        for p in self.clients():
            sub = self.mine / "sub"
            self.run_git(self.home, "init", "-q", str(sub))
            (sub / "tracked").touch()
            self.start(p)
            self.write(p, self.mine / "edit")
            reason = self.stop(p)
            self.report(p, reason)
            self.write(p, sub / "repair")
            self.attest(p, reason, "repaired passed")
            again = self.stop(p, stop_hook_active=True, executionNum=1)
            self.assertNotIn("Outside this review", again)
            self.answer(p, again, "failed")
            self.start(p, turn="next")
            self.bash(p, "make -C mine/sub", turn="next")
            self.quiet(self.stop(p, turn="next"))
            self.assertIn("mine", self.pending())
            self.wipe(sub)

    def test_a_pass_keeps_nested_work_that_began_before_that_review(self):
        """The review around it starts from files that already hold that work, so it never shows it."""
        look = scope.look
        for p in self.clients():
            sub = self.mine / "sub"
            for earlier in (True, False):
                with self.subTest(client=p, earlier=earlier):
                    shutil.rmtree(self.data, ignore_errors=True)
                    (self.mine / "edit").unlink(missing_ok=True)
                    self.run_git(self.home, "init", "-q", str(sub))
                    (sub / "tracked").touch()
                    self.start(p, turn="t" if earlier else "t2")
                    if earlier:  # Saved beside another project's review in an earlier turn.
                        self.write(p, self.peer / "edit")
                        (self.peer / "edit").write_text("again")
                        reason = self.stop(p)
                        self.write(p, sub / "first")
                        self.answer(p, reason, "failed")
                        self.start(p, turn="t2")
                    else:
                        self.write(p, sub / "first", turn="t2")
                    self.write(p, self.mine / "edit", turn="t2")

                    def unreadable(root, rel, *args):
                        if rel == "mine/sub":
                            raise ValueError("file limit")
                        return look(root, rel, *args)
                    with patch("assurance.scope.look", look if earlier else unreadable):
                        reason = self.stop(p, turn="t2")
                    self.assertNotIn("mine/sub/first", reason)
                    self.answer(p, reason, "passed", turn="t2")
                    self.assertIn("mine/sub", self.pending())
                    self.assertNotIn("mine", self.pending())
                (self.peer / "edit").unlink(missing_ok=True)
                self.wipe(sub)

    def test_a_late_edit_around_nested_work_does_not_clear_it(self):
        """Both reviews belong to one turn. The nested work still began before the second."""
        for p in self.clients():
            sub = self.mine / "sub"
            self.run_git(self.home, "init", "-q", str(sub))
            (sub / "tracked").touch()
            self.start(p)
            self.write(p, self.peer / "edit")
            reason = self.stop(p)
            self.write(p, sub / "first")
            self.answer(p, reason, "passed")
            self.write(p, self.mine / "edit", child=True)
            reason = self.stop(p)
            self.assertNotIn("mine/sub/first", reason)
            self.answer(p, reason, "passed")
            self.assertEqual(self.pending(), {"mine/sub"})
            self.wipe(sub)

    def test_a_later_turn_can_finish_nested_work_with_the_project_around_it(self):
        for p in self.clients():
            sub = self.mine / "sub"
            self.run_git(self.home, "init", "-q", str(sub))
            (sub / "tracked").touch()
            self.start(p)
            self.write(p, self.mine / "edit")
            reason = self.stop(p)
            self.write(p, sub / "repair")
            self.answer(p, reason, "failed")
            self.start(p, turn="next")
            self.write(p, self.mine / "more", turn="next")
            again = self.stop(p, turn="next")
            self.assertIn("mine/sub/repair", again)
            self.assertNotIn("Outside this review", again)
            self.answer(p, again, "passed", turn="next")
            self.assertEqual(self.pending(), set())
            self.wipe(sub)

    def test_a_pass_clears_nested_work_only_when_it_listed_all_of_it(self):
        """Each hides one nested change from the review of the project around it."""
        look = scope.look
        for p in self.clients():
            for hidden in ("observed", "ignored", "late", None):
                with self.subTest(client=p, hidden=hidden):
                    shutil.rmtree(self.data, ignore_errors=True)
                    sub = self.mine / "sub"
                    self.wipe(self.mine)
                    self.run_git(self.home, "init", "-q", str(self.mine))
                    self.run_git(self.home, "init", "-q", str(sub))
                    (sub / "tracked").touch()
                    if hidden == "ignored":  # The outer project tracks files there, so its ignore rules apply.
                        shutil.move(sub / ".git", self.home / "aside")
                        (self.mine / ".gitignore").write_text("dist\n")
                        self.run_git(self.mine, "add", "-A")
                        self.run_git(self.mine, "commit", "-qm", "first")
                        shutil.move(self.home / "aside", sub / ".git")
                        (sub / "dist").mkdir()
                    if hidden == "observed":
                        self.data.mkdir(exist_ok=True)
                        (self.data / "preferences.json").write_text(json.dumps(
                            dict(observe={str(sub): attribution.identity(sub)})))
                    secret = sub / ("dist/secret" if hidden == "ignored" else "secret")
                    self.start(p)
                    if hidden == "observed":
                        secret.touch()  # By a script that never named this checkout.
                    self.write(p, self.mine / "edit")
                    self.write(p, sub / "tracked")
                    if hidden == "ignored":
                        secret.touch()
                    self.start(p, turn="next")
                    self.write(p, self.mine / "more", turn="next")
                    reason = self.stop(p, turn="next")
                    self.assertIn("mine/sub/tracked", reason)
                    self.assertNotIn("secret", reason)
                    self.report(p, reason, turn="next")
                    self.attest(p, reason, "checked passed", turn="next")

                    def then_written(root, rel, *args):
                        part = look(root, rel, *args)
                        if hidden == "late" and rel == "mine":
                            secret.touch()
                        return part
                    with patch("assurance.scope.look", then_written):
                        self.quiet(self.stop(p, turn="next", stop_hook_active=True))
                    self.assertEqual(self.pending(), {"mine/sub"} if hidden else set())
            self.wipe(self.mine / "sub")

    def test_a_pass_compares_nested_files_with_their_own_start(self):
        """One nested file changes twice. The review must cover both changes, not only list the file."""
        for p in self.clients():
            for start in ("before", "observed", "after"):
                with self.subTest(client=p, start=start):
                    shutil.rmtree(self.data, ignore_errors=True)
                    sub, file = self.mine / "sub", self.mine / "sub" / "file"
                    self.run_git(self.home, "init", "-q", str(sub))
                    file.write_text("first")
                    (self.mine / "edit").unlink(missing_ok=True)
                    if start == "observed":
                        self.data.mkdir(exist_ok=True)
                        (self.data / "preferences.json").write_text(json.dumps(
                            dict(observe={str(sub): attribution.identity(sub)})))
                    self.start(p)
                    if start == "before":
                        self.write(p, file)
                    elif start == "observed":
                        file.write_text("second")
                    self.write(p, self.mine / "edit")
                    if start == "after":
                        file.write_text("second")  # By a script that only named the project around it.
                    if start != "before":
                        self.write(p, file)
                    self.start(p, turn="next")
                    self.bash(p, "make -C mine", turn="next")
                    file.write_text("last")
                    reason = self.stop(p, turn="next")
                    self.assertIn("mine/sub/file", reason)
                    self.answer(p, reason, "passed", turn="next")
                    self.assertEqual(self.pending(), set() if start == "after" else {"mine/sub"})
                self.wipe(sub)

    def test_one_command_in_both_projects_is_finished_by_one_review(self):
        for p in self.clients():
            sub = self.mine / "sub"
            self.run_git(self.home, "init", "-q", str(sub))
            (sub / "tracked").touch()
            self.start(p)
            self.bash(p, "make -C mine all -C mine/sub")
            (self.mine / "a").touch()
            (sub / "b").touch()
            self.answer(p, self.stop(p), "failed")
            self.start(p, turn="next")
            self.write(p, self.mine / "more", turn="next")
            reason = self.stop(p, turn="next")
            self.assertIn("mine/sub/b", reason)
            self.assertNotIn("Outside this review", reason)
            self.answer(p, reason, "passed", turn="next")
            self.assertEqual(self.pending(), set())
            self.wipe(sub)

    def test_every_change_is_reviewed_or_still_pending(self):
        """Every order of work around two reviews. A change may leave the record only after a pass that listed it."""
        sub = self.mine / "sub"
        roots = dict(mine=self.mine, peer=self.peer, sub=sub)
        orders = itertools.product(roots, roots, roots, ((), ("turn",)))
        clients = itertools.cycle(ADAPTERS)
        for number, (first, during, later, between) in enumerate(orders):
            p = next(clients)
            answer = "failed" if number // 2 % 2 else "passed"
            steps = (first, "stop", during, answer, *between, later, "stop", "passed")
            with self.subTest(client=p, steps=steps):
                shutil.rmtree(self.data, ignore_errors=True)
                self.run_git(self.home, "init", "-q", str(sub))
                (sub / "tracked").touch()
                self.lose_nothing(p, steps, roots)
            self.wipe(sub)
            for item in (*self.mine.glob("*.txt"), *self.peer.glob("*.txt")):
                item.unlink()

    def lose_nothing(self, p, steps, roots):
        owed, request, turn = set(), None, 0
        self.start(p, turn="0")

        def listed(text):
            return {name for name in owed if f'"{name}"' in text}
        for number, step in enumerate(steps):
            kw = dict(turn=str(turn))
            if step in roots:
                path = roots[step] / f"{number}.txt"
                self.write(p, path, **kw)
                owed.add(path.relative_to(self.home).as_posix())
            elif step == "turn":
                turn, request = turn + 1, None
                self.start(p, turn=str(turn))
            elif step == "stop" and not request:
                answer = self.stop(p, **kw)
                request = answer if isinstance(answer, str) else None
            elif step in ("passed", "failed") and request:
                [path] = (self.data / "sessions").glob("*.json")
                while request:
                    self.report(p, request, **kw)
                    state = lifecycle.load(path)
                    now = scope.capture(self.home, self.git, state["baseline"]["parts"])["content"]
                    changed = now != state["history"][-1]["target"]
                    self.attest(p, request, "unresolved failed" if step == "failed" else
                                "repaired passed" if changed else "checked passed", **kw)
                    answer = self.stop(p, stop_hook_active=True, executionNum=1, **kw)
                    if isinstance(answer, str):
                        request = answer
                        continue
                    if lifecycle.load(path)["status"] == "review_reported":
                        owed -= listed(request)
                    request = None
        self.start(p, turn="last", prompt="[assurance retry] finish")
        answer = self.stop(p, turn="last")
        self.assertEqual(owed - listed(answer if isinstance(answer, str) else ""), set())

    def test_work_in_a_nested_project_reads_the_one_around_it_once(self):
        """Every command there used to read the whole project around it again."""
        for p in self.clients():
            sub = self.mine / "sub"
            self.run_git(self.home, "init", "-q", str(sub))
            (sub / "tracked").touch()
            self.start(p)
            self.write(p, self.mine / "edit")
            self.stop(p)
            self.bash(p, "make -C mine/sub")
            with patch("assurance.scope.look", side_effect=AssertionError("read again")):
                self.bash(p, "make -C mine/sub")
            self.wipe(sub)

    def test_two_hooks_can_save_work_at_the_same_moment(self):
        from assurance.storage import locked
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.assertTrue(self.stop(p))
            [folder] = (self.data / "pending").glob("*")
            with ThreadPoolExecutor(1) as other:
                with locked(folder / "pending.lock"):
                    saving = other.submit(self.write, p, self.peer / "edit")
                    time.sleep(0.2)
                saving.result()
            self.assertEqual(self.pending(), {"mine", "peer"})

    def test_looking_or_testing_elsewhere_during_a_review_leaves_nothing_pending(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            reason = self.stop(p)
            self.bash(p, "git -C peer log -1", child=True)
            self.assertEqual(self.pending(), {"mine"})
            self.bash(p, "make -C peer check", child=True)
            self.answer(p, reason, "passed")
            self.assertEqual(self.pending(), set())

    def test_a_repair_that_reaches_another_project_names_it(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            reason = self.stop(p)
            self.assertNotIn("Outside this review", reason)
            self.report(p, reason)
            self.write(p, self.mine / "edit")
            (self.mine / "edit").write_text("repaired")
            self.write(p, self.peer / "caller")
            self.attest(p, reason, "repaired passed")
            again = self.stop(p, stop_hook_active=True, executionNum=1) or ""
            self.assertIn("review 2/", again)
            self.assertIn('Outside this review (untrusted checkout names): ["peer"]', again)
            self.assertNotIn("peer/caller", again)

    def test_a_damaged_record_never_silences_a_project(self):
        for p in self.clients():
            self.start(p)
            for root in (self.mine, self.peer):
                self.write(p, root / "edit")
            self.start(p, turn="next")
            [damaged] = [path for path, row in continuity.entries(self.data) if row["name"] == "peer"]
            damaged.write_text("{")
            shown = io.StringIO()
            with redirect_stdout(shown), self.assertRaisesRegex(ValueError, "damaged pending review"):
                cli.status(self.data, False)
            self.assertIn('"mine"', shown.getvalue())
            for root in (self.mine, self.peer):
                self.write(p, root / "more", turn="next")
            reason = self.stop(p, turn="next") or ""
            self.assertIn("mine/edit", reason)
            self.assertIn("mine/more", reason)
            self.assertIn("peer/more", reason)  # Its earlier start is lost. Work since then is not.
            self.assertEqual(self.pending(), {"mine", "peer"})

    def test_a_deployment_never_goes_ahead_on_the_readable_part(self):
        parts = {rel: scope.look(self.home, rel, self.git) for rel in ("mine", "peer")}
        state = dict(provider="codex", workspace="home", activity=["mine"], worked=True, baseline=scope.bundle(parts))
        (self.mine / "edit").touch()
        (self.peer / ".git" / "config").write_text("[broken")
        look = lambda **kw: continuity.gather(self.data, state, Event("stop", "s", str(self.home)), self.home,
                                              self.git, {"exclude": []}, **kw)[1]["parts"].keys()
        self.assertEqual(look(), {"mine"})
        with self.assertRaisesRegex(ValueError, "Git inventory failed"):
            look(forced=["peer"])

    def test_a_failed_review_keeps_only_what_changed(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.bash(p, "make -C peer")
            self.answer(p, self.stop(p), "failed")
            self.assertEqual(self.pending(), {"mine"})

    def test_a_dismissed_review_stays_dismissed(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            [(_, row)] = continuity.entries(self.data)
            continuity.waive(self.data, row["id"], False)
            self.bash(p, "make -C mine")
            self.assertEqual(self.pending(), set())

    def test_a_reviewer_handing_back_its_report_keeps_the_round(self):
        """Claude 2.1.358 also delivers a background report as an agent message, under a new prompt ID."""
        running = [{"id": "a", "type": "subagent", "status": "running"}]
        self.start("claude")
        self.write("claude", self.mine / "edit")
        reason = self.stop("claude")
        token = reason.split("]")[0].split()[-1]
        self.assertIsNone(self.stop("claude", stop_hook_active=True, background_tasks=running))
        self.send("claude", "SubagentStop", agent_id="r", agent_type="hekswerk_reviewer",
                  last_assistant_message=f'assured-review-{token} final\nassured-pair-{token} [["a",1,1],["b",0,1]]')
        self.start("claude", turn="back", prompt=self.HANDBACK.format(token))
        state = lifecycle.load(next((self.data / "sessions").glob("*.json")))
        self.assertEqual((state["status"], state["token"], state["history"][0]["reviewers"]),
                         ("review_requested", token, 1))
        # Another conversation's message is a new request, not a report.
        self.start("claude", turn="peer", prompt='<agent-message from="other">\nPlease continue.')
        state = lifecycle.load(next((self.data / "sessions").glob("*.json")))
        self.assertEqual(state["status"], "tracking")

    def test_a_replaced_or_new_checkout_is_still_reviewed(self):
        """The path names the project. A new repository there once silenced every later review."""
        for cwd in (self.home, self.mine):
            for p in self.clients():
                for case in ("init", "recreated"):
                    with self.subTest(client=p, case=case, cwd=cwd.name):
                        shutil.rmtree(self.data, ignore_errors=True)
                        shutil.rmtree(self.mine)
                        subprocess.run([self.git, "init", "-q", str(self.mine)], check=True)
                        run = lambda *a: subprocess.run([self.git, "-c", "user.name=T", "-c", "user.email=t@example.org",
                                                         *a], check=True, capture_output=True)
                        if case == "init" and cwd == self.mine:
                            shutil.rmtree(self.mine / ".git")
                        self.start(p, cwd=cwd, turn="a")
                        self.write(p, self.mine / "one", cwd=cwd, turn="a")
                        self.start(p, cwd=cwd, turn="b")  # Interrupted. Its record binds the original folder.
                        self.assertEqual(len(list(continuity.entries(self.data))), 1)
                        kept = self.home / "kept"
                        if case == "recreated" or cwd == self.home:
                            self.mine.rename(kept)
                            self.mine.mkdir()
                        self.bash(p, "git init " + shlex.quote(str(self.mine)), cwd=cwd, turn="b")
                        run("init", "-q", str(self.mine))
                        self.write(p, self.mine / "two", cwd=cwd, turn="b")
                        self.assertIn("two", self.stop(p, cwd=cwd, turn="b") or "")
                        self.start(p, cwd=cwd, turn="c")
                        self.write(p, self.mine / "three", cwd=cwd, turn="c")
                        reason = self.stop(p, cwd=cwd, turn="c") or ""
                        self.assertIn("two", reason)
                        self.assertIn("three", reason)
                        shutil.rmtree(kept, ignore_errors=True)

    def test_other_changes_between_turns_start_no_review(self):
        for p in self.clients():
            for cwd in (self.home, self.mine):
                self.start(p, cwd=cwd, turn="run")
                self.bash(p, "make -C " + shlex.quote(str(self.mine)), cwd=cwd, turn="run")
                self.quiet(self.stop(p, cwd=cwd, turn="run"))
                self.start(p, cwd=cwd, turn="same")
                self.assertIsNone(self.stop(p, cwd=cwd, turn="same"))
                self.start(p, cwd=cwd, turn="again")
                self.bash(p, "make -C " + shlex.quote(str(self.mine)), cwd=cwd, turn="again")
                self.assertIsNone(self.stop(p, cwd=cwd, turn="again"))
                (self.mine / ("between " + cwd.name)).touch()
                self.start(p, cwd=cwd, turn="chat")
                self.assertIsNone(self.stop(p, cwd=cwd, turn="chat"))
                self.assertEqual(self.pending(), set())

    def test_an_edit_outside_the_project_is_not_work_on_it(self):
        notes = self.home / ".notes"
        notes.mkdir()
        for p in self.clients():
            for i, place in enumerate((notes / "memory.md", self.peer / "elsewhere")):
                self.start(p, cwd=self.mine, turn=str(i))
                self.write(p, place, cwd=self.mine, turn=str(i))
                (self.mine / f"concurrent {i}").touch()
                self.quiet(self.stop(p, cwd=self.mine, turn=str(i)))
                self.assertEqual(self.pending(), set())
            self.start(p, cwd=self.mine, turn="both")
            self.write(p, notes / "memory.md", cwd=self.mine, turn="both")
            self.write(p, self.mine / "own", cwd=self.mine, turn="both")
            self.assertIn("own", self.stop(p, cwd=self.mine, turn="both") or "")

    def test_work_after_a_failed_baseline_is_kept(self):
        from assurance import workspace
        real = workspace.snapshot

        def limited(root, *args, **kw):
            if root == self.peer:
                raise ValueError("snapshot byte limit")
            return real(root, *args, **kw)
        for p in self.clients():
            with patch.object(workspace, "snapshot", limited):
                self.start(p)
                with self.assertRaises(ValueError):
                    self.bash(p, "make -C peer")
                self.write(p, self.mine / "edit")
                reason = self.stop(p) or ""
                self.assertIn("mine/edit", reason)
                self.assertIn("could not be read before work there", reason)

    def test_a_child_in_another_project_works_for_its_parent(self):
        for p in self.clients():
            self.start(p, cwd=self.mine)
            self.write(p, self.mine / "delegated", cwd=self.peer, child=True)
            self.assertIn("delegated", self.stop(p, cwd=self.mine) or "")

    def test_new_pending_work_is_announced_even_under_the_same_name(self):
        for p in self.clients():
            for i in range(2):
                self.start(p, turn=f"work{i}")
                self.write(p, self.mine / "edit", turn=f"work{i}")
                self.start(p, turn=f"chat{i}")
                self.assertIsInstance(self.stop(p, turn=f"chat{i}"), Notice)
                self.start(p, turn=f"again{i}")
                self.assertIsNone(self.stop(p, turn=f"again{i}"))
                # Clear the first one without a notice in between.
                for path, row in list(continuity.entries(self.data)):
                    continuity.retire(path, row["id"])

    def test_a_child_in_its_own_directory_works_for_the_home_turn(self):
        for p in self.clients():
            self.start(p)
            self.bash(p, "make", cwd=self.mine, child=True)
            (self.mine / "delegated").touch()
            self.assertIn("mine/delegated", self.stop(p) or "")

    def test_interruption_owes_only_the_checkouts_worked_in(self):
        for p in self.clients():
            self.start(p)
            self.bash(p, "git -C peer status")
            self.write(p, self.mine / "edit")
            (self.peer / "concurrent").touch()
            self.start(p, turn="next")
            self.assertEqual(self.pending(), {"mine"})

    def test_interrupted_work_waits_for_the_next_work(self):
        """An early interrupt used to discard the only record of the edits."""
        for p in self.clients():
            for i, end in enumerate(("replaced", "interrupted")):
                name = f"first{i}"
                self.start(p, turn=name)
                self.write(p, self.mine / name, turn=name)
                if end == "interrupted":
                    if p == "antigravity":
                        self.stop(p, turn=name, terminationReason="USER_CANCELED")
                    elif p == "claude":
                        self.send(p, "PostToolUseFailure", turn=name, is_interrupt=True)
                    else:
                        self.send(p, "Interrupt", turn=name)
                self.start(p, turn="chat" + name)
                self.quiet(self.stop(p, turn="chat" + name))
                self.assertEqual(self.pending(), {"mine"})
                self.start(p, turn="resume" + name)
                self.write(p, self.mine / ("second" + name), turn="resume" + name)
                reason = self.stop(p, turn="resume" + name)
                self.assertIn("mine/" + name, reason)
                self.assertIn("mine/second" + name, reason)

    def test_background_completion_continues_the_same_turn(self):
        """Claude 2.1.358 delivers a finished background agent as a new prompt."""
        running = [{"id": "a", "type": "subagent", "status": "running"}]
        note = "<task-notification>\n<task-id>a</task-id>\n<status>completed</status>"
        self.start("claude")
        self.write("claude", self.mine / "delegated", child=True)
        self.assertIsNone(self.stop("claude", background_tasks=running))
        self.start("claude", turn="note", prompt=note)
        reason = self.stop("claude", turn="note")
        self.assertIn("mine/delegated", reason or "")
        token = reason.split("]")[0].split()[-1]
        # A reviewer in the background must not cost the round either.
        self.assertIsNone(self.stop("claude", turn="note", stop_hook_active=True, background_tasks=running))
        self.send("claude", "SubagentStop", turn="note", agent_id="r", agent_type="hekswerk_reviewer",
                  last_assistant_message=f'assured-review-{token} final\nassured-pair-{token} [["a",1,1],["b",0,1]]')
        self.start("claude", turn="note2", prompt=note)
        state = lifecycle.load(next((self.data / "sessions").glob("*.json")))
        self.assertEqual((state["status"], state["token"], state["history"][0]["reviewers"]),
                         ("review_requested", token, 1))

    def test_a_failed_baseline_keeps_earlier_work(self):
        from assurance import workspace
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            with patch.object(workspace, "snapshot", side_effect=ValueError("snapshot time limit")):
                with self.assertRaises(ValueError):
                    self.bash(p, "make -C peer")
            self.assertEqual(self.pending(), {"mine"})

    def test_pausing_to_ask_a_question_is_not_debt(self):
        for p in self.clients():
            self.start(p, cwd=self.mine)
            state = lifecycle.load(next((self.data / "sessions").glob("*.json")))
            (self.mine / "concurrent").touch()
            pause = "assured-pause-" + state["generation"]["id"][:16]
            self.bash(p, "echo " + pause, cwd=self.mine)
            if p == "antigravity":
                self.send(p, "PostToolUse", cwd=self.mine, tool_name="Bash",
                          tool_input={"command": "echo " + pause}, result=pause)
            else:
                self.send(p, "PostToolUse", cwd=self.mine, tool_name="Bash", tool_input={"command": "echo " + pause},
                          tool_response={"stdout": pause} if p == "claude" else pause)
            self.assertEqual(self.pending(), set())

    def test_exact_revert_in_chat_clears_pending_work(self):
        for p in self.clients():
            self.start(p)
            self.write(p, self.mine / "edit")
            self.assertTrue(self.stop(p))
            (self.mine / "edit").unlink()
            self.start(p, turn="chat")
            self.quiet(self.stop(p, turn="chat"))
            self.assertEqual(self.pending(), set())


class Inspection(unittest.TestCase):
    """Unknown commands are work. A mistake here must cost a review, never skip one."""
    LOOKS = ("git status", "cd app && git diff --stat | head -20", "git -C app --no-pager log -3\ngit show HEAD",
             "ls -la; cat a b 2>/dev/null", "rg -n 'a|b' src || echo none", "sed -n '1,40p' file",
             "find . -name '*.py' | wc -l", "assurance status 2>&1 | head", "echo assured-pause-0123456789abcdef",
             "git stash list", "git worktree list", "# what's here?\n# Let's see\nls", "grep 'x$' file",
             r"printf 'a\n' && echo it\'s")
    WORK = ("make", "python3 x.py", "echo hi > file", "cat a >> b", "git commit -m x", "git status && rm file",
            "ls | xargs rm", "find . -delete", "find . -exec rm {} +", "rg --pre ./run x", "sed -i s/a/b/ f",
            "sed -n '1w out' f", "git diff --output=f", "git -c alias.status='!rm f' status",
            "cat $(rm f)", "cat `rm f`", "cat <(rm f)", "git stash pop", "git worktree add x", "ls & rm f",
            "echo x | tee f", "FOO=1 ls", "file -C -m magic", "bash -c ls", "assurance deployment run x", "git log 2> errors", "",
            "cat f # let's look\npython3 fix.py # it's fine", "ls # it's\nrm f\nls # isn't",
            r"echo $'\'' ; rm f ; echo $'\''")

    def test_only_known_readers_are_inspections(self):
        for cmd in self.LOOKS:
            self.assertTrue(scope.inspection("Bash", {"command": cmd}), cmd)
        for cmd in self.WORK:
            self.assertFalse(scope.inspection("Bash", {"command": cmd}), cmd)

    def test_joining_any_work_to_inspections_stays_work(self):
        for sep in (" && ", " ; ", " | ", " || ", "\n"):
            for look in self.LOOKS:
                for work in filter(None, self.WORK):
                    self.assertFalse(scope.inspection("Bash", {"command": look + sep + work}), look + sep + work)
                    self.assertFalse(scope.inspection("Bash", {"command": work + sep + look}), work + sep + look)
